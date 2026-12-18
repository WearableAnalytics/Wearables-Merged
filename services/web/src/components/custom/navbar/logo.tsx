import React from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { BrandLogo } from '@/components/branding/BrandLogo';
import { getDefaultAuthenticatedPath } from '@/lib/userAccess';

export const Logo: React.FC = () => {
  const { user } = useAuth();
  const targetPath = user ? getDefaultAuthenticatedPath(user) : '/';

  return (
    <Link
      to={targetPath}
      onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
      className="flex shrink-0 items-center cursor-pointer"
      aria-label="Go to home"
    >
      <BrandLogo
        logoType="horizontal"
        alt="Charité Wearables platform"
        className="h-10 w-auto"
        containerClassName="rounded-full border border-border/70 bg-card/40 px-4 py-0 shadow-[var(--shadow-card)] transition-shadow transition-transform duration-200 backdrop-blur-lg hover:shadow-lg hover:scale-[1.05]"
      />
    </Link>
  );
};
